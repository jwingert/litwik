import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { type JSX, useState } from 'react';

import { documentsApi, type SentRound, type SharedCheck, type SharedRound } from '../documentsApi';
import { plural } from '../lib/text';
import { ErrorNote, Spinner } from './common';

interface Props {
  wiki: string;
  doc: string;
  /** Pandoc is there to write the Word file */
  canSend: boolean;
  /** Word is there to compare two rounds */
  canTrack: boolean;
  /** save what is typed and not saved yet, so the copy to share has the text on screen */
  beforeAct: () => Promise<void>;
  /** review this returned copy (its round, and its place among that round's copies) over the draft */
  onOpen: (n: number, returned: number) => void;
}

/** Rounds of review in Word: write the file to send, take in the copies that come back, open one to review. */
export function ReviewPanel({ wiki, doc, canSend, canTrack, beforeAct, onOpen }: Props): JSX.Element {
  const queryClient = useQueryClient();
  const rounds = useQuery({ queryKey: ['rounds', wiki, doc], queryFn: () => documentsApi.rounds(wiki, doc), staleTime: 0 });
  const [note, setNote] = useState('');
  const [tracked, setTracked] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [sent, setSent] = useState<SentRound | null>(null);
  const [checked, setChecked] = useState<SharedCheck | null>(null);

  const list = rounds.data ?? [];
  const latest = list.length ? list[list.length - 1] : undefined;
  const anyShared = list.some((r) => r.shared !== '');

  const reload = async (): Promise<void> => {
    await Promise.all([queryClient.invalidateQueries({ queryKey: ['rounds', wiki, doc] }), queryClient.invalidateQueries({ queryKey: ['round', wiki, doc] })]);
  };

  const run = async (label: string, work: () => Promise<void>): Promise<void> => {
    setBusy(label);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy('');
    }
  };

  const send = (): Promise<void> =>
    run('send', async () => {
      await beforeAct();
      const made = await documentsApi.sendRound(wiki, doc, note.trim(), tracked && list.length > 0);
      setSent(made);
      setNote('');
      const link = document.createElement('a');
      link.href = made.url;
      link.download = '';
      link.click();
      await reload();
    });

  const upload = (file: File | undefined): void => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () =>
      void run('upload', async () => {
        const state = await documentsApi.returned(wiki, doc, file.name, String(reader.result).split(',')[1] ?? '');
        await reload();
        onOpen(state.n, state.returned.length - 1);
      });
    reader.onerror = () => setError(new Error(`${file.name} could not be read.`));
    reader.readAsDataURL(file);
  };

  const checkShared = (): Promise<void> =>
    run('shared', async () => {
      const result = await documentsApi.checkShared(wiki, doc);
      setChecked(result);
      await reload();
      const taken = result.rounds.filter((r) => r.state === 'taken');
      const last = taken[taken.length - 1];
      if (last && last.state === 'taken') onOpen(last.n, last.returned);
    });

  return (
    <div className="panel">
      <h4>Make a copy to share</h4>
      <div className="review__send">
        <input className="input" placeholder="A note for yourself: who it goes to" value={note} onChange={(e) => setNote(e.target.value)} aria-label="Note for this round" />
        {latest ? (
          <label className="small" title={canTrack ? '' : 'Needs Microsoft Word on this machine'}>
            <input type="checkbox" checked={tracked && canTrack} disabled={!canTrack} onChange={(e) => setTracked(e.target.checked)} /> Show what changed since round{' '}
            {latest.n} as tracked changes
          </label>
        ) : null}
        <button type="button" className="btn primary" disabled={!canSend || busy !== ''} onClick={() => void send()}>
          <Download size={14} /> {busy === 'send' ? 'Writing the copy' : `Make a Word copy (round ${(latest?.n ?? 0) + 1})`}
        </button>
      </div>
      {!canSend ? <p className="flag small">Writing the Word file needs Pandoc, which was not found on this machine.</p> : null}
      {sent ? (
        <div className="review__made small" role="status">
          <b>Copy made · round {sent.n}</b>
          <span>
            Downloaded, and kept at <code>{sent.shared || sent.path}</code>
          </span>
          <span>Not sent yet: email the file, or sync that folder.</span>
          {sent.warnings.length ? (
            <span className="flag">
              {plural(sent.warnings.length, 'warning')}: {sent.warnings.slice(0, 2).join(' ')}
            </span>
          ) : null}
        </div>
      ) : (
        <p className="muted small">
          A Word file to edit with tracked changes and comments.
        </p>
      )}

      <h4>Bring changes back</h4>
      <p style={{ margin: '0 16px 6px' }}>
        <input
          type="file"
          accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          aria-label="A reviewed Word file"
          disabled={list.length === 0 || busy !== ''}
          onChange={(e) => {
            upload(e.target.files?.[0]);
            e.target.value = '';
          }}
        />{' '}
        <button type="button" className="btn small" disabled={busy !== '' || !anyShared} onClick={() => void checkShared()}>
          Check shared copy
        </button>
      </p>
      {list.length === 0 ? <p className="muted small">Make a copy to share first.</p> : null}
      {busy === 'upload' ? <Spinner label="Reading the file" /> : null}
      {busy === 'shared' ? <Spinner label="Checking the shared copy" /> : null}
      {checked && checked.rounds.length ? (
        <div className="small" style={{ margin: '0 16px 6px' }}>
          {checked.rounds.map((r) => (
            <div key={r.n}>
              Round {r.n}: {sharedLine(r)}
            </div>
          ))}
        </div>
      ) : null}
      {error ? <ErrorNote error={error} /> : null}

      {rounds.isLoading ? <Spinner /> : null}
      {list.length ? <h4>Rounds</h4> : null}
      {[...list].reverse().map((r) => (
        <div className="review__round" key={r.n}>
          <div className="review__roundhead">
            <span>
              <b>Round {r.n}</b> <span className="muted">· {r.sent}</span>
              {r.tracked ? <span className="badge accent">tracked</span> : null}
            </span>
            <a className="small" href={documentsApi.roundUrl(wiki, doc, r)} download>
              Download
            </a>
          </div>
          {r.note ? <div className="muted small">{r.note}</div> : null}
          {r.returned.length === 0 ? <div className="muted small">Nothing back yet.</div> : null}
          {r.returned.map((c, k) => (
            <button type="button" className="review__copy" key={k} onClick={() => onOpen(r.n, k)}>
              <span className="review__copyname">{c.name}</span>
              <span className={`badge ${c.open ? 'warn' : 'ok'}`}>{c.open ? `${c.open} of ${c.items} open` : c.items ? 'done' : 'no changes'}</span>
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

/** What a check of the shared copy found for one round, in words. */
function sharedLine(r: SharedRound): string {
  switch (r.state) {
    case 'taken':
      return `taken in, ${r.items} items`;
    case 'unchanged':
      return 'no change since it was sent';
    case 'seen':
      return 'already taken in';
    case 'missing':
      return `not found at ${r.file}`;
    case 'unreadable':
      return `could not be read: ${r.why}`;
  }
}
