import { ChevronLeft, ChevronRight } from 'lucide-react';
import { type JSX, useEffect, useState } from 'react';

import type { ReturnedCopy } from '../documentsApi';
import { acceptable, openCount } from '../lib/review';
import { Spinner } from './common';

interface Props {
  /** the round the copy came back for */
  n: number;
  /** undefined while it is read */
  copy: ReturnedCopy | undefined;
  busy: boolean;
  error: unknown;
  /** what the service said about the last decision */
  said: string;
  showDecided: boolean;
  onShowDecided: (on: boolean) => void;
  onStep: (by: 1 | -1) => void;
  onAcceptAll: () => void;
  onClose: () => void;
}

/** The strip above the page while a returned copy is reviewed. */
export function ReviewBar({ n, copy, busy, error, said, showDecided, onShowDecided, onStep, onAcceptAll, onClose }: Props): JSX.Element {
  const [sure, setSure] = useState(false);
  const [listed, setListed] = useState(false);
  useEffect(() => {
    if (!sure) return undefined;
    const timer = window.setTimeout(() => setSure(false), 4000);
    return () => window.clearTimeout(timer);
  }, [sure]);
  const open = copy ? openCount(copy) : 0;
  const waiting = copy ? acceptable(copy).length : 0;
  const repeats = copy?.repeats ?? [];
  return (
    <div className="reviewbar" role="toolbar" aria-label="Review">
      {copy ? <b className="reviewbar__name">{copy.name}</b> : error ? null : <Spinner />}
      <span className="muted">round {n}</span>
      {copy ? <span className={`badge ${open ? 'warn' : 'ok'}`}>{open} open</span> : null}
      <button type="button" className="btn small" title="Previous" aria-label="Previous" disabled={!open} onClick={() => onStep(-1)}>
        <ChevronLeft size={14} />
      </button>
      <button type="button" className="btn small" title="Next" aria-label="Next" disabled={!open} onClick={() => onStep(1)}>
        <ChevronRight size={14} />
      </button>
      <span className={`reviewbar__line${error ? ' bad' : ''}`} role="status">
        {error ? (error instanceof Error ? error.message : String(error)) : said}
      </span>
      {waiting ? (
        <button
          type="button"
          className="btn small"
          disabled={busy}
          onClick={() => {
            setSure(!sure);
            if (sure) onAcceptAll();
          }}
        >
          {sure ? `Yes, accept ${waiting}` : `Accept all ${waiting} tracked`}
        </button>
      ) : null}
      <button type="button" className="btn small toggle" aria-pressed={showDecided} onClick={() => onShowDecided(!showDecided)}>
        Decided
      </button>
      {repeats.length ? (
        <span className="pop">
          <button type="button" className="btn small toggle" aria-pressed={listed} onClick={() => setListed(!listed)}>
            Repeats {repeats.length}
          </button>
          {listed ? (
            <div className="popover reviewbar__repeats">
              <b>Repeated endings, left out</b>
              {repeats.map((one, i) => (
                <p key={i}>“…{one.text.trim()}”</p>
              ))}
            </div>
          ) : null}
        </span>
      ) : null}
      <button type="button" className="btn small" onClick={onClose}>
        Close
      </button>
    </div>
  );
}
