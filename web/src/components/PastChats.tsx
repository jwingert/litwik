import { History } from 'lucide-react';
import { type JSX, useEffect, useRef, useState } from 'react';

import { agentApi, type PastChat } from '../agentApi';
import { Spinner } from './common';

/** When a chat was last used: `Today 14:05`, or `Dec 20` before today. */
function usedAt(updated: number): string {
  const at = new Date(updated);
  if (at.toDateString() !== new Date().toDateString()) return at.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  return `Today ${at.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`;
}

/**
 * The button with the wiki's past chats, asked for each time it opens. One per wiki (its `key`): another wiki closes it.
 * `disabled` while the agents are being listed: a chat reopens with the pane's agent and model, not known before that.
 */
export function PastChats({ wiki, disabled, onPick }: { wiki: string; disabled: boolean; onPick: (past: PastChat) => void }): JSX.Element {
  const [open, setOpen] = useState(false);
  const [chats, setChats] = useState<PastChat[] | null>(null); // null while they are asked for
  const [error, setError] = useState('');
  const pop = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    let latest = true; // closed or opened again since: the answer is dropped
    setChats(null);
    setError('');
    agentApi.past(wiki).then(
      (answer) => {
        if (latest) setChats(answer.chats);
      },
      (e: unknown) => {
        if (latest) setError(e instanceof Error ? e.message : String(e));
      },
    );
    return () => {
      latest = false;
    };
  }, [open, wiki]);

  useEffect(() => {
    if (!open) return;
    const elsewhere = (event: MouseEvent): void => {
      if (!pop.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') setOpen(false);
    };
    // (while the event goes down, so that a view that stops it does not keep the menu open)
    document.addEventListener('mousedown', elsewhere, true);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('mousedown', elsewhere, true);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  return (
    <span className="pop" ref={pop}>
      <button type="button" className="btn small" aria-haspopup="menu" aria-expanded={open} disabled={disabled} onClick={() => setOpen((o) => !o)}>
        <History size={13} /> Past chats
      </button>
      {open ? (
        <div className="popover menu pastchats" role="menu" aria-label="Past chats">
          {error ? <div className="pastchats__note">{error}</div> : chats === null ? <Spinner /> : chats.length === 0 ? <div className="pastchats__note muted">None yet</div> : null}
          {error ? null : chats?.map((past) => (
            <button
              key={past.id}
              type="button"
              role="menuitem"
              title={past.title}
              onClick={() => {
                setOpen(false);
                onPick(past);
              }}
            >
              <span className="pastchats__title">{past.title}</span>
              <span className="pastchats__about muted">
                {past.label} · {usedAt(past.updated)}
              </span>
            </button>
          ))}
        </div>
      ) : null}
    </span>
  );
}
