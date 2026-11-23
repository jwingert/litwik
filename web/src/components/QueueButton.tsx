import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type JSX, useState } from 'react';

import type { Work } from '../api';
import { queuedOf, queueState } from '../lib/runs';
import { type QueueList, queueKey, runsApi } from '../runsApi';

/** "Ingest first" for a work that is not in the wiki yet: it goes to the end of the ingest queue, which the next
    weekly run takes before the papers it chooses by priority. A queued work shows where it stands instead, and can be
    taken out. Nothing is shown for a work already in the wiki, or while the queue cannot be read. */
export function QueueButton({ wiki, work }: { wiki: string; work: Pick<Work, 'id' | 'citekey'> }): JSX.Element | null {
  const queryClient = useQueryClient();
  const queue = useQuery({
    queryKey: queueKey(wiki),
    queryFn: ({ signal }) => runsApi.queue(wiki, signal),
    staleTime: 30_000,
    retry: false,
    enabled: !work.citekey,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (work.citekey || !queue.data) return null;

  const act = async (todo: () => Promise<QueueList>): Promise<void> => {
    setBusy(true);
    setError('');
    try {
      queryClient.setQueryData(queueKey(wiki), await todo());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const item = queuedOf(queue.data.items, work.id);
  const failed = error ? (
    <span className="flag" style={{ display: 'block', maxWidth: 280, whiteSpace: 'normal', textAlign: 'right' }}>
      {error}
    </span>
  ) : null;
  if (!item)
    return (
      <span className="queuebutton">
        <button
          type="button"
          className="btn small"
          disabled={busy}
          title="Put this paper in the ingest queue: the next weekly run reads it in full before the papers it chooses by priority"
          onClick={() => void act(() => runsApi.enqueue(wiki, work.id))}
        >
          Ingest first
        </button>
        {failed}
      </span>
    );
  const waiting = queue.data.items.filter((i) => i.state === 'queued');
  const state = queueState(item);
  const label = item.state === 'queued' ? `queued #${waiting.indexOf(item) + 1}` : state.label;
  return (
    <span className="queuebutton">
      <span className={`badge ${state.tone}`} title={state.about}>
        {label}
      </span>{' '}
      <button type="button" className="btn small" disabled={busy} title="Take it out of the ingest queue" onClick={() => void act(() => runsApi.dequeue(wiki, item.openalex))}>
        Remove
      </button>
      {failed}
    </span>
  );
}
